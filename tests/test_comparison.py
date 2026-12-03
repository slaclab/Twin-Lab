import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from twin_lab import comparison

REVISION = "example-" + "a" * 64
BUNDLE = "b" * 64

CATALOG = """
import os
import sys
import time
from pathlib import Path

def read_revision(revision):
    return {"revision_id": revision}

def resolve_revision_runtime(revision, *, bundle_id, offline):
    assert offline and revision and bundle_id
    root = Path(__file__).resolve().parents[2]
    with (root / "preflights").open("a") as f:
        f.write(revision + " " + bundle_id + "\\n")
    if (root / "slow-preflight").exists():
        time.sleep(5)
    if (root / "legacy").exists():
        print("Using verified legacy artifact", file=sys.stderr)
    if (root / "fail-preflight").exists():
        raise ValueError("fixture bundle not installed")
    return root / "fixture-store" / bundle_id
"""

VIEWER = """
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", required=True)
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--offline", action="store_true", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    print("Comparison identity: " + json.dumps({
        "side": os.environ.get("TWIN_LAB_COMPARISON_SIDE"),
        "software": os.environ.get("TWIN_LAB_COMPARISON_SOFTWARE"),
    }), flush=True)
    root = Path(__file__).resolve().parents[2]
    with (root / "started").open("a") as f:
        f.write(str(os.getpid()) + " " + args.revision + " " + args.bundle + "\\n")
    if (root / "fail-start").exists():
        raise SystemExit(7)
    if (root / "no-http").exists():
        print("Press Escape in Meshcat or Ctrl-C here to stop.", flush=True)
        time.sleep(10)
    server = HTTPServer(("127.0.0.1", args.port), Handler)
    if not (root / "no-ready").exists():
        print("Press Escape in Meshcat or Ctrl-C here to stop.", flush=True)
    server.serve_forever()
"""


def worktree(path: Path) -> Path:
    package = path / "src" / "twin_lab"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "cad_catalog.py").write_text(CATALOG)
    (package / "collision_viewer.py").write_text(VIEWER)
    drake = path / "src" / "pydrake"
    drake.mkdir()
    (drake / "__init__.py").write_text("")
    (drake / "geometry.py").write_text("")
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "add", "src"], check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=Test",
                    "-c", "user.email=test@example.com", "commit", "-qm", "fixture"], check=True)
    return path


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def inputs(tmp_path):
    root = worktree(tmp_path / "left")
    other = worktree(tmp_path / "right")
    log = tmp_path / "logs"
    log.mkdir()
    left_port, right_port = free_port(), free_port()
    while right_port == left_port:
        right_port = free_port()
    args = [
        "cad", "--worktree", str(root), "--python", sys.executable,
        "--left-revision", REVISION, "--right-revision", REVISION,
        "--left-bundle", BUNDLE, "--right-bundle", BUNDLE,
        "--left-port", str(left_port), "--right-port", str(right_port),
        "--log-dir", str(log), "--startup-timeout", "2",
        "--min-available-memory-mib", "0",
    ]
    return root, other, log, args


def run(args):
    return subprocess.run([sys.executable, "-m", "twin_lab.comparison", *args],
                          capture_output=True, text=True, timeout=15)


def wait_for(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    pytest.fail("timed out waiting for fixture")


def test_plan_checks_both_sides_without_viewers(inputs):
    root, _, log, args = inputs
    result = run([*args, "--plan"])
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("offline preflight OK") == 2
    assert result.stderr.count("Browser identity labels unavailable") == 2
    assert "Plan complete" in result.stdout
    assert len((root / "preflights").read_text().splitlines()) == 2
    assert not (root / "started").exists()
    assert list(log.iterdir()) == []


def test_offline_failure_checks_both_and_starts_neither(inputs):
    root, _, log, args = inputs
    (root / "fail-preflight").touch()
    result = run(args)
    assert result.returncode == 2
    assert result.stderr.count("ValueError: fixture bundle not installed") == 2
    assert len((root / "preflights").read_text().splitlines()) == 2
    assert not (root / "started").exists()
    assert list(log.iterdir()) == []


def test_port_conflict_never_starts_or_kills_existing_server(inputs):
    root, _, _, args = inputs
    with socket.socket() as listener:
        listener.bind(("0.0.0.0", 0))
        listener.listen()
        args[args.index("--left-port") + 1] = str(listener.getsockname()[1])
        result = run(args)
        assert result.returncode == 2
        assert "unavailable" in result.stderr
        assert listener.fileno() >= 0
        assert not (root / "started").exists()


def test_waits_for_first_readiness_and_cleans_up_on_failure(inputs):
    root, _, log, args = inputs
    (root / "no-ready").touch()
    args[args.index("--startup-timeout") + 1] = "0.5"
    result = run(args)
    assert result.returncode == 2
    assert "readiness timed out" in result.stderr
    lines = (root / "started").read_text().splitlines()
    assert len(lines) == 1
    with pytest.raises(ProcessLookupError):
        os.kill(int(lines[0].split()[0]), 0)
    assert len(list(log.iterdir())) == 1


def test_ready_message_without_http_is_not_ready(inputs):
    root, _, _, args = inputs
    (root / "no-http").touch()
    args[args.index("--startup-timeout") + 1] = "0.5"
    result = run(args)
    assert result.returncode == 2
    assert "readiness timed out" in result.stderr
    lines = (root / "started").read_text().splitlines()
    assert len(lines) == 1
    with pytest.raises(ProcessLookupError):
        os.kill(int(lines[0].split()[0]), 0)


def test_preflight_timeout_and_legacy_notes(inputs):
    root, _, _, args = inputs
    (root / "legacy").touch()
    result = run([*args, "--plan"])
    assert result.returncode == 0
    assert result.stderr.count("Using verified legacy artifact") == 2
    (root / "slow-preflight").touch()
    result = run([*args, "--preflight-timeout", "0.2"])
    assert result.returncode == 2
    assert result.stderr.count("offline preflight timed out") == 2
    assert not (root / "started").exists()


def test_both_ready_and_sigterm_cleans_up(inputs, tmp_path):
    root, _, log, args = inputs
    output = tmp_path / "output"
    out = output.open("w")
    process = subprocess.Popen([sys.executable, "-m", "twin_lab.comparison", *args],
                               stdout=out, stderr=subprocess.PIPE, text=True)
    try:
        wait_for(lambda: (root / "started").exists()
                 and len((root / "started").read_text().splitlines()) == 2)
        wait_for(lambda: len(list(log.iterdir())) == 2 and all(
            comparison.READY_MARKER in path.read_text() for path in log.iterdir()))
        wait_for(lambda: "Both viewers ready" in output.read_text())
        process.send_signal(signal.SIGTERM)
        _, stderr = process.communicate(timeout=10)
        stdout = output.read_text()
        assert process.returncode == 0, stderr
        assert stdout.count("READY http://localhost:") == 2
        assert "Both viewers ready" in stdout
        for path in log.iterdir():
            side = "left" if path.stem.endswith("-left") else "right"
            assert f'"side": "{side}"' in path.read_text()
            commit = subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
            ).strip()
            assert f'"software": "{commit}"' in path.read_text()
        for line in (root / "started").read_text().splitlines():
            with pytest.raises(ProcessLookupError):
                os.kill(int(line.split()[0]), 0)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()
        out.close()


def test_software_isolates_worktrees_and_interpreters(inputs, tmp_path):
    left, right, _, args = inputs
    alternate_python = tmp_path / "other-python"
    alternate_python.symlink_to(sys.executable)
    args[:5] = ["software", "--left-worktree", str(left), "--left-python", sys.executable,
                "--right-worktree", str(right), "--right-python", str(alternate_python)]
    args[args.index("--right-revision") + 1] = "other-" + "c" * 64
    args[args.index("--right-bundle") + 1] = "d" * 64
    result = run([*args, "--plan"])
    assert result.returncode == 0, result.stderr
    assert REVISION in (left / "preflights").read_text()
    assert "other-" + "c" * 64 in (right / "preflights").read_text()
    assert "d" * 64 in (right / "preflights").read_text()
    assert str(right) in result.stdout
    assert "--offline" in result.stdout


def test_second_viewer_failure_stops_first(inputs, tmp_path):
    left, right, log, args = inputs
    alternate_python = tmp_path / "other-python"
    alternate_python.symlink_to(sys.executable)
    args[:5] = ["software", "--left-worktree", str(left), "--left-python", sys.executable,
                "--right-worktree", str(right), "--right-python", str(alternate_python)]
    (right / "fail-start").touch()
    result = run(args)
    assert result.returncode == 2
    assert "left: READY" in result.stdout
    assert "exited (7)" in result.stderr
    assert len(list(log.iterdir())) == 2
    for root in (left, right):
        assert (root / "preflights").exists()
        pid = int((root / "started").read_text().split()[0])
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_missing_dependency_fails_preflight_before_viewers(inputs):
    root, _, log, args = inputs
    (root / "src" / "twin_lab" / "collision_viewer.py").write_text(
        "import missing_fixture_dependency\n"
    )
    result = run(args)
    assert result.returncode == 2
    assert "missing_fixture_dependency" in result.stderr
    assert not (root / "started").exists()
    assert list(log.iterdir()) == []


def test_rejects_non_exact_identifiers_and_same_software_paths(inputs):
    root, _, _, args = inputs
    args[args.index("--left-revision") + 1] = "example-aaaaaaaa"
    result = run([*args, "--plan"])
    assert result.returncode == 2
    assert "full CAD revision ID" in result.stderr
    args[args.index("--left-revision") + 1] = REVISION
    args[:5] = ["software", "--left-worktree", str(root), "--left-python", sys.executable,
                "--right-worktree", str(root), "--right-python", sys.executable]
    result = run([*args, "--plan"])
    assert result.returncode == 2
    assert "separate worktrees" in result.stderr


def test_memory_admission_refuses_before_starting_any_viewer(inputs, monkeypatch, capsys):
    root, _, log, args = inputs
    args[-1] = "2048"
    monkeypatch.setattr(comparison, "available_memory_bytes", lambda: 2048 * 1024**2 - 1)
    assert comparison.main(args) == 2
    assert "Insufficient RAM" in capsys.readouterr().err
    assert not (root / "started").exists()
    assert not list(log.iterdir())


@pytest.mark.parametrize("phase", ["startup", "second-admission", "running"])
def test_memory_pressure_stops_only_owned_viewers(inputs, monkeypatch, capsys, phase):
    root, _, _, args = inputs
    args[-1] = "2048"
    original_wait = comparison._wait_ready
    ready = []

    def wait(side, *arguments):
        original_wait(side, *arguments)
        ready.append(side.name)

    def available():
        count = len((root / "started").read_text().splitlines()) if (
            root / "started"
        ).exists() else 0
        if (phase == "startup" and count == 1
                or phase == "second-admission" and ready == ["left"]
                or phase == "running" and len(ready) == 2):
            return 1024 * 1024**2
        return 64 * 1024**3

    monkeypatch.setattr(comparison, "_wait_ready", wait)
    monkeypatch.setattr(comparison, "available_memory_bytes", available)
    with socket.socket() as unrelated:
        unrelated.bind(("127.0.0.1", 0))
        unrelated.listen()
        assert comparison.main(args) == 2
        assert unrelated.fileno() >= 0
    assert "Insufficient RAM" in capsys.readouterr().err
    for line in (root / "started").read_text().splitlines():
        with pytest.raises(ProcessLookupError):
            os.kill(int(line.split()[0]), 0)
    assert len(ready) == {"startup": 0, "second-admission": 1, "running": 2}[phase]


def test_second_admission_reserves_measured_peak_with_margin(monkeypatch):
    monkeypatch.setattr(comparison, "available_memory_bytes", lambda: 6000 * 1024**2)
    with pytest.raises(ValueError, match="estimated for the next viewer"):
        comparison._check_memory(2048, expected_bytes=4000 * 1024**2)
    comparison._check_memory(2048, expected_bytes=(6000 - 2048) * 1024**2)


def test_unknown_memory_requires_explicit_opt_out(monkeypatch):
    monkeypatch.setattr(comparison, "available_memory_bytes", lambda: None)
    with pytest.raises(ValueError, match="explicitly disable"):
        comparison._check_memory(2048)
    comparison._check_memory(0)


def test_comparison_environment_overrides_inherited_identity(inputs, monkeypatch):
    root, _, _, _ = inputs
    monkeypatch.setenv("TWIN_LAB_COMPARISON_SIDE", "left")
    monkeypatch.setenv("TWIN_LAB_COMPARISON_SOFTWARE", "wrong inherited software")
    source = root / "src" / "twin_lab" / "__init__.py"
    source.write_text("# tracked change\n")
    side = comparison._side("right", str(root), sys.executable, REVISION, BUNDLE, 7001)
    env = side.environment()
    assert env["TWIN_LAB_COMPARISON_SIDE"] == "right"
    assert env["TWIN_LAB_COMPARISON_SOFTWARE"] == side.software
    assert side.software.endswith(" (tracked changes present)")
