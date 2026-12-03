from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import pytest

from twin_lab import meshcat_ui


class _FakeMeshcat:
    def __init__(self, port: int = 7000) -> None:
        self._port = port

    def port(self) -> int:
        return self._port

    def web_url(self) -> str:  # pragma: no cover - present only to catch accidental use
        raise AssertionError("announce_viewer must not report the bound host as the URL")


def test_announce_viewer_prints_a_localhost_url(capsys, monkeypatch) -> None:
    """The printed URL is the fallback whenever the browser cannot be launched."""

    monkeypatch.setattr(meshcat_ui, "wsl_ipv4_address", lambda: None)
    monkeypatch.setattr(meshcat_ui, "open_in_browser", lambda url: None)

    meshcat_ui.announce_viewer("Collision viewer", _FakeMeshcat(7001))

    assert capsys.readouterr().out == "Collision viewer: http://localhost:7001\n"


def test_announce_viewer_opens_the_localhost_url(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(meshcat_ui, "wsl_ipv4_address", lambda: None)
    monkeypatch.setattr(meshcat_ui, "open_in_browser", opened.append)

    meshcat_ui.announce_viewer("Collision viewer", _FakeMeshcat(7002))

    assert opened == ["http://localhost:7002"]


def test_announce_viewer_can_leave_the_browser_alone(monkeypatch) -> None:
    monkeypatch.setattr(meshcat_ui, "wsl_ipv4_address", lambda: None)
    monkeypatch.setattr(
        meshcat_ui,
        "open_in_browser",
        lambda url: pytest.fail("open_browser=False must not launch a browser"),
    )

    meshcat_ui.announce_viewer("Collision viewer", _FakeMeshcat(), open_browser=False)


def test_open_in_browser_hands_wsl_urls_to_windows(monkeypatch) -> None:
    """WSL has no Linux browser, so the URL has to cross to the Windows default one."""

    calls: list[list[str]] = []
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu-26.04")
    monkeypatch.setattr(
        meshcat_ui.shutil,
        "which",
        lambda name: "/mnt/c/WINDOWS/explorer.exe" if name == "explorer.exe" else None,
    )
    monkeypatch.setattr(
        meshcat_ui.subprocess,
        "run",
        lambda cmd, **kw: calls.append(cmd) or _completed(cmd, 1),
    )
    monkeypatch.setattr(
        meshcat_ui.webbrowser,
        "open",
        lambda url: pytest.fail("must not fall back to the Linux browser under WSL"),
    )

    meshcat_ui.open_in_browser("http://localhost:7000")

    assert calls == [["/mnt/c/WINDOWS/explorer.exe", "http://localhost:7000"]]


def test_open_in_browser_prefers_powershell_over_explorer(monkeypatch) -> None:
    """explorer.exe silently fails from a Linux cwd, so a working launcher must win."""

    calls: list[list[str]] = []
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu-26.04")
    monkeypatch.setattr(
        meshcat_ui.shutil,
        "which",
        lambda name: f"/mnt/c/{name}" if name in ("powershell.exe", "explorer.exe") else None,
    )
    monkeypatch.setattr(
        meshcat_ui.subprocess,
        "run",
        lambda cmd, **kw: calls.append(cmd) or _completed(cmd, 0),
    )

    meshcat_ui.open_in_browser("http://localhost:7000")

    assert len(calls) == 1
    assert calls[0][0] == "/mnt/c/powershell.exe"
    assert "http://localhost:7000" in calls[0][-1]


def test_set_viewer_status_reports_standby_and_completion() -> None:
    """FPS_JS maps these codes to the readout text, so they must stay in step."""

    calls: list[tuple[str, str, float]] = []

    class _Meshcat:
        def SetProperty(self, path: str, prop: str, value: float) -> None:  # noqa: N802
            calls.append((path, prop, value))

    meshcat = _Meshcat()
    meshcat_ui.set_viewer_status(meshcat, meshcat_ui.STATUS_STANDBY)
    meshcat_ui.set_viewer_status(meshcat, meshcat_ui.STATUS_COMPLETE)
    meshcat_ui.set_viewer_status(meshcat, meshcat_ui.STATUS_NONE)

    assert calls == [
        (meshcat_ui.STATUS_PATH, "renderOrder", 1.0),
        (meshcat_ui.STATUS_PATH, "renderOrder", 2.0),
        (meshcat_ui.STATUS_PATH, "renderOrder", 0.0),
    ]
    assert '1: "standby"' in meshcat_ui.FPS_JS
    assert '2: "playback complete"' in meshcat_ui.FPS_JS
    assert 'status === "playback complete" ? "twinlab-complete" : ""' in meshcat_ui.FPS_JS
    assert ".twinlab-complete { color: #79dc8c; }" in meshcat_ui.PANEL_CSS


def test_scrub_js_targets_the_playback_position_slider() -> None:
    """The scrubber is a relocated Drake slider, so the label must match exactly."""

    from twin_lab.stage_cad_viewer import SCRUB_LABEL

    assert f'var LABEL = "{SCRUB_LABEL}"' in meshcat_ui.SCRUB_JS
    assert "twinlab-scrub" in meshcat_ui.SCRUB_JS
    assert "#twinlab-scrub" in meshcat_ui.PANEL_CSS


def test_set_viewer_mode_distinguishes_playback_and_live_modes() -> None:
    """Both modes just move joints on screen, so the source has to be stated."""

    calls: list[tuple[str, str, float]] = []

    class _Meshcat:
        def SetProperty(self, path: str, prop: str, value: float) -> None:  # noqa: N802
            calls.append((path, prop, value))

    meshcat = _Meshcat()
    meshcat_ui.set_viewer_mode(meshcat, meshcat_ui.MODE_ARCHIVE)
    meshcat_ui.set_viewer_mode(meshcat, meshcat_ui.MODE_LIVE)
    meshcat_ui.set_viewer_mode(meshcat, meshcat_ui.MODE_CONTINUOUS_PLAYBACK)

    assert calls == [
        (meshcat_ui.MODE_PATH, "renderOrder", 1.0),
        (meshcat_ui.MODE_PATH, "renderOrder", 2.0),
        (meshcat_ui.MODE_PATH, "renderOrder", 3.0),
    ]
    assert '1: "fixed playback mode"' in meshcat_ui.FPS_JS
    assert '2: "live"' in meshcat_ui.FPS_JS
    assert '3: "continuous playback mode"' in meshcat_ui.FPS_JS
    assert 'moving ? "twinlab-warning" : ""' in meshcat_ui.FPS_JS
    assert ".twinlab-warning { color: #f3d36b; }" in meshcat_ui.PANEL_CSS


def test_should_open_browser_respects_the_global_opt_out(monkeypatch) -> None:
    """Repeated viewer restarts would otherwise keep stacking up new tabs."""

    monkeypatch.delenv("TWIN_LAB_NO_BROWSER", raising=False)
    assert meshcat_ui.should_open_browser() is True
    assert meshcat_ui.should_open_browser(False) is False

    monkeypatch.setenv("TWIN_LAB_NO_BROWSER", "1")
    assert meshcat_ui.should_open_browser() is False

    monkeypatch.setenv("TWIN_LAB_NO_BROWSER", "0")
    assert meshcat_ui.should_open_browser() is True


def _completed(cmd, returncode: int):
    return subprocess.CompletedProcess(cmd, returncode)


def test_set_motors_moving_reports_state_on_the_readout_node() -> None:
    """FPS_JS reads this node's visibility, so the path and property must match it."""

    calls: list[tuple[str, str, bool]] = []

    class _Meshcat:
        def SetProperty(self, path: str, prop: str, value: bool) -> None:  # noqa: N802
            calls.append((path, prop, value))

    meshcat_ui.set_motors_moving(_Meshcat(), True)
    meshcat_ui.set_motors_moving(_Meshcat(), False)

    assert calls == [
        (meshcat_ui.MOTORS_PATH, "visible", True),
        (meshcat_ui.MOTORS_PATH, "visible", False),
    ]
    assert 'readNode("twinlab_motors")' in meshcat_ui.FPS_JS
    assert meshcat_ui.MOTORS_PATH == "/twinlab_motors"


def test_set_playback_time_reports_epoch_seconds_on_the_readout_node() -> None:
    """FPS_JS formats this number locally, so it must arrive as epoch seconds."""

    calls: list[tuple[str, str, float]] = []

    class _Meshcat:
        def SetProperty(self, path: str, prop: str, value: float) -> None:  # noqa: N802
            calls.append((path, prop, value))

    meshcat_ui.set_playback_time(_Meshcat(), 1787782441.5)

    assert calls == [(meshcat_ui.TIME_PATH, "renderOrder", 1787782441.5)]
    assert 'readNode("twinlab_time")' in meshcat_ui.FPS_JS
    assert "renderOrder" in meshcat_ui.FPS_JS
    assert meshcat_ui.TIME_PATH == "/twinlab_time"


def test_open_in_browser_survives_a_missing_browser(monkeypatch) -> None:
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)

    def refuse(url: str) -> bool:
        raise webbrowser.Error("no runnable browser")

    monkeypatch.setattr(meshcat_ui.webbrowser, "open", refuse)

    meshcat_ui.open_in_browser("http://localhost:7000")


def test_announce_viewer_adds_the_lan_url_under_wsl(capsys, monkeypatch) -> None:
    monkeypatch.setattr(meshcat_ui, "wsl_ipv4_address", lambda: "172.28.1.5")
    monkeypatch.setattr(meshcat_ui, "open_in_browser", lambda url: None)

    meshcat_ui.announce_viewer("Collision viewer", _FakeMeshcat())

    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Collision viewer: http://localhost:7000"
    assert out[1] == "From another machine: http://172.28.1.5:7000"


def test_wsl_ipv4_address_is_none_off_wsl(monkeypatch) -> None:
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)

    assert meshcat_ui.wsl_ipv4_address() is None


def test_viewer_params_bind_the_ipv4_wildcard() -> None:
    """An IPv6-wildcard bind never reaches /proc/net/tcp, where VS Code looks for servers."""

    pytest.importorskip("pydrake")

    assert meshcat_ui.viewer_params().host == "0.0.0.0"
    assert meshcat_ui.viewer_params().show_stats_plot is False
    assert meshcat_ui.viewer_params(show_stats_plot=True).show_stats_plot is True


def test_viewer_params_can_pin_an_isolated_port() -> None:
    pytest.importorskip("pydrake")

    assert meshcat_ui.viewer_params(port=7101).port == 7101


def test_the_page_is_told_the_same_view_directions_python_frames_with() -> None:
    """A second copy of the directions in the JavaScript would be free to drift."""

    settings = json.loads(meshcat_ui.VIEW_SETTINGS_JS.split("=", 1)[1].rstrip(";"))

    assert settings["isometric"] == list(meshcat_ui.ISOMETRIC_DIRECTION)
    assert settings["trimetric"] == list(meshcat_ui.TRIMETRIC_DIRECTION)
    assert settings["fit"] == meshcat_ui.FRAMING_DISTANCE


def test_the_patched_page_carries_the_view_cube(tmp_path) -> None:
    source = tmp_path / "meshcat.html"
    source.write_text("<head><title>Drake MeshCat</title></head><body></body>", encoding="utf-8")

    html = meshcat_ui._patched_html(source)

    assert "twinlab-view-cube" in html
    assert ".dg.main .cr.boolean .property-name { width: calc(100% - 28px)" in html
    assert ".dg.main .cr.boolean .c { width: 28px" in html
    # Both later scripts read these, so they have to be in the page ahead of them.
    assert html.index("TWINLAB_VIEWS =") < html.index("window.twinlab.modelBox =")
    assert html.index("window.twinlab.modelBox =") < html.index("window.twinlab.modelBox()")


def test_comparison_identity_preserves_full_ids_and_escapes_metadata() -> None:
    from html import escape

    revision = "assembly-" + "a" * 64
    bundle = "b" * 64
    software = "c" * 40 + ' (tracked changes present) </script><img src=x onerror="bad()">'
    html = meshcat_ui._comparison_html("left", revision, bundle, software)
    assert "LEFT comparison" in html
    assert "assembly / aaaaaaaaaaaa" in html
    assert f"<code>{revision}</code>" in html
    assert f"<code>{bundle}</code>" in html
    assert escape(software) in html
    assert '</script><img src=x' not in html


def test_comparison_pages_are_isolated_and_restore_resources_on_failure(monkeypatch) -> None:
    pytest.importorskip("pydrake")
    monkeypatch.setenv("DRAKE_RESOURCE_ROOT", "/previous/resource/root")
    revision = "assembly-" + "a" * 64
    with pytest.raises(RuntimeError, match="fixture viewer failure"):
        with meshcat_ui.comparison_page(
            side="left", revision=revision, bundle="b" * 64, software="c" * 40,
        ):
            left = Path(os.environ["DRAKE_RESOURCE_ROOT"])
            left_html = (left / "drake/geometry/meshcat.html").read_text()
            with meshcat_ui.comparison_page(
                side="right", revision=revision, bundle="d" * 64, software="e" * 40,
            ):
                right = Path(os.environ["DRAKE_RESOURCE_ROOT"])
                right_html = (right / "drake/geometry/meshcat.html").read_text()
                assert left != right
                assert left_html.count('id="twinlab-comparison"') == 1
                assert right_html.count('id="twinlab-comparison"') == 1
                assert "LEFT comparison" not in right_html
                assert "RIGHT comparison" not in left_html
                assert (left / "drake/geometry/meshcat.html").read_text() == left_html
            assert os.environ["DRAKE_RESOURCE_ROOT"] == str(left)
            assert not right.exists()
            raise RuntimeError("fixture viewer failure")
    assert not left.exists()
    assert os.environ["DRAKE_RESOURCE_ROOT"] == "/previous/resource/root"


@pytest.mark.parametrize("side,software", [("left", None), (None, "abc"), ("other", "abc")])
def test_partial_or_invalid_comparison_identity_is_rejected(side, software) -> None:
    with pytest.raises(ValueError, match="Comparison labels require"):
        with meshcat_ui.comparison_page(
            side=side, revision="assembly-" + "a" * 64, bundle="b" * 64, software=software,
        ):
            pytest.fail("invalid identity must not open a viewer")


def test_comparison_viewer_sigterm_releases_temporary_page(tmp_path) -> None:
    pytest.importorskip("pydrake")
    installed = tmp_path / ("b" * 64)
    installed.mkdir()
    (installed / "runtime.json").write_text(json.dumps({"collision_mode": "convex"}))
    ready = tmp_path / "ready"
    code = """
import os
import sys
import time
from pathlib import Path
from twin_lab import cad_catalog, collision_viewer
root, ready = map(Path, sys.argv[1:])
cad_catalog.read_revision = lambda *a: {"revision_id": "assembly-" + "a"*64}
cad_catalog.resolve_revision_runtime = lambda *a, **kw: root
def run(*a, **kw):
    ready.write_text(os.environ["DRAKE_RESOURCE_ROOT"])
    time.sleep(60)
collision_viewer.run_collision_viewer = run
sys.argv = ["slac-collision", "--revision", "assembly-aaaaaaaa", "--offline"]
collision_viewer.main()
"""
    env = {
        **os.environ,
        "TWIN_LAB_STORAGE_ROOT": str(tmp_path / "store"),
        "TWIN_LAB_COMPARISON_SIDE": "left",
        "TWIN_LAB_COMPARISON_SOFTWARE": "c" * 40,
    }
    process = subprocess.Popen(
        [sys.executable, "-c", code, str(installed), str(ready)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists(), "fixture viewer did not start"
        resource_root = Path(ready.read_text())
        assert resource_root.is_dir()
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, stdout + stderr
        assert not resource_root.exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
