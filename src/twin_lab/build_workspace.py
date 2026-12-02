"""Persistent, exclusively locked workspaces for explicit artifact builds."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .paths import storage_root

SCHEMA = "twin-lab-build-job/v1"


def job_id(identity: dict[str, Any]) -> str:
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _write_state(job: Path, state: dict[str, Any]) -> None:
    temporary = job / "state.json.new"
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, job / "state.json")


def _read_state(job: Path) -> dict[str, Any]:
    try:
        state = json.loads((job / "state.json").read_text(encoding="utf-8"))
        if state["schema"] != SCHEMA or state["status"] not in {
            "running", "failed", "completed", "tainted",
        }:
            raise ValueError("unrecognized state")
        if job_id(state["identity"]) != job.name:
            raise ValueError("identity mismatch")
        return state
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Invalid build job state at {job}; refusing reuse") from error


@contextmanager
def _lock(job: Path):
    with (job / "lock").open("a+b") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f"Build job is already in use: {job}") from error
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def build_job(root: Path, identity: dict[str, Any], current_identity):
    job = root / job_id(identity)
    job.mkdir(parents=True, exist_ok=True)
    with _lock(job):
        state_path = job / "state.json"
        if state_path.exists():
            state = _read_state(job)
            if state["identity"] != identity:
                raise ValueError(f"Build job identity mismatch: {job}")
            if state["status"] == "running":
                raise RuntimeError(
                    f"Build job was interrupted: {job}. Confirm old workers have exited, "
                    "then use the build_workspace recover command."
                )
            if state["status"] == "tainted":
                raise RuntimeError(f"Build job has changed inputs and cannot be reused: {job}")
        else:
            if (job / "work").exists():
                raise ValueError(f"Build job has work but no state; refusing reuse: {job}")
            state = {"schema": SCHEMA, "identity": identity}
        if current_identity() != identity:
            raise ValueError("CAD review or generator changed before the build started")
        state.update(status="running", error=None)
        _write_state(job, state)
        print(f"Build job: {job}", flush=True)
        try:
            yield job
            if current_identity() != identity:
                raise ValueError("CAD review or generator changed during the build")
        except BaseException as error:
            try:
                unchanged = current_identity() == identity
            except Exception:
                unchanged = False
            state.update(
                status="failed" if unchanged else "tainted",
                error=f"{type(error).__name__}: {error}",
            )
            _write_state(job, state)
            raise
        else:
            state.update(status="completed", error=None)
            _write_state(job, state)


def list_jobs(root: Path) -> list[dict[str, Any]]:
    result = []
    if not root.is_dir():
        return result
    for job in sorted(root.iterdir()):
        if not job.is_dir():
            continue
        try:
            state = _read_state(job)
            try:
                with _lock(job):
                    active = False
            except RuntimeError:
                active = True
            status = "active" if active else (
                "interrupted" if state["status"] == "running" else state["status"]
            )
            result.append({**state, "job": job.name, "path": str(job), "status": status})
        except ValueError as error:
            result.append({
                "job": job.name, "path": str(job), "status": "invalid", "error": str(error),
            })
    return result


def recover(job: Path) -> None:
    if not job.is_dir():
        raise FileNotFoundError(job)
    with _lock(job):
        state = _read_state(job)
        if state["status"] != "running":
            raise ValueError(f"Job is not interrupted: {job}")
        state.update(status="failed", error="Interrupted; operator confirmed workers stopped")
        _write_state(job, state)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List local job identities and status as JSON")
    reset = commands.add_parser("recover", help="Allow retry after an unclean interruption")
    reset.add_argument("job", help="Full job ID shown by list")
    reset.add_argument("--confirm-stopped", action="store_true")
    args = parser.parse_args()
    try:
        root = storage_root() / "build-jobs"
        if args.command == "list":
            print(json.dumps(list_jobs(root), indent=2, sort_keys=True))
        else:
            if not args.confirm_stopped:
                raise ValueError("Confirm that all former build workers have exited")
            if len(args.job) != 64 or any(c not in "0123456789abcdef" for c in args.job):
                raise ValueError("Expected a full hexadecimal job ID")
            recover(root / args.job)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"Build workspace: {error}\n")


if __name__ == "__main__":
    main()
