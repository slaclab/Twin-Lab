import pytest

from twin_lab import memory


def test_headroom_respects_host_and_cgroup_ancestor_limits(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "meminfo").write_text("MemAvailable: 8192000 kB\n")
    (proc / "self/cgroup").write_text("0::/parent/child\n")
    root = tmp_path / "cgroups"
    child = root / "parent/child"
    child.mkdir(parents=True)
    monkeypatch.setattr(memory, "PROC", proc)
    monkeypatch.setattr(memory, "CGROUP_ROOT", root)
    monkeypatch.setattr(memory.sys, "platform", "linux")
    assert memory.available_memory_bytes() == 8192000 * 1024
    (child / "memory.max").write_text("max")
    (root / "parent/memory.max").write_text(str(4 * 1024**3))
    (root / "parent/memory.current").write_text(str(3 * 1024**3))
    assert memory.available_memory_bytes() == 1024**3
    (child / "memory.max").write_text(str(512 * 1024**2))
    (child / "memory.current").write_text(str(600 * 1024**2))
    assert memory.available_memory_bytes() == 0


def test_memory_read_errors_are_not_silently_treated_as_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "PROC", tmp_path)
    monkeypatch.setattr(memory.sys, "platform", "linux")
    with pytest.raises(FileNotFoundError):
        memory.available_memory_bytes()
