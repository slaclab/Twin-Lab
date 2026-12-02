#!/usr/bin/env python3
"""Run both old and new collision viewer versions side-by-side.

This script loads the 43841 stage stack collision viewer for both the baseline
(v1) and complete-baseline (v2) bundle versions simultaneously, each on its own
port, so they can be compared side-by-side.

Usage:
    python3 run_dual_viewers.py
"""

import subprocess
import sys
import time
from pathlib import Path


def main() -> None:
    """Launch both collision viewers."""

    repo_root = Path(__file__).parent.resolve()
    
    # Ports for the two viewers
    port_v1 = 7000
    port_v2 = 7001
    
    print("=" * 70)
    print("Launching Twin-Lab collision viewers (both versions)")
    print("=" * 70)
    print()
    
    # Build the command for v1 (baseline)
    cmd_v1 = [
        sys.executable, "-m", "twin_lab.collision_viewer",
        "--offline",
        "--revision", "dsg-000043841-948f9e9f88204dd7a830cc5660375761bfe9807de72a8d18f8ac879abc2e86c8",
        "--port", str(port_v1),
    ]
    
    # Build the command for v2 (complete-baseline)  
    cmd_v2 = [
        sys.executable, "-m", "twin_lab.collision_viewer",
        "--offline",
        "--bundle", "4a977e1d80898540f6801b04c2fb7f3479a528b541a5ce2eea359b1e87d22989",
        "--revision", "dsg-000043841-948f9e9f88204dd7a830cc5660375761bfe9807de72a8d18f8ac879abc2e86c8",
        "--port", str(port_v2),
    ]
    
    print(f"Starting viewer 1 (baseline v1) on port {port_v1}...")
    print(f"  Command: {' '.join(cmd_v1)}")
    print()
    
    # Start first viewer
    try:
        proc_v1 = subprocess.Popen(
            cmd_v1,
            cwd=repo_root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except Exception as e:
        print(f"Failed to start first viewer: {e}", file=sys.stderr)
        sys.exit(1)
    
    # Give it a moment to start
    time.sleep(2)
    
    print(f"Starting viewer 2 (complete-baseline v2) on port {port_v2}...")
    print(f"  Command: {' '.join(cmd_v2)}")
    print()
    
    # Start second viewer
    try:
        proc_v2 = subprocess.Popen(
            cmd_v2,
            cwd=repo_root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except Exception as e:
        print(f"Failed to start second viewer: {e}", file=sys.stderr)
        proc_v1.terminate()
        sys.exit(1)
    
    print()
    print("=" * 70)
    print("Both viewers are running!")
    print("=" * 70)
    print()
    print(f"  Viewer 1 (baseline): http://localhost:{port_v1}")
    print(f"  Viewer 2 (complete): http://localhost:{port_v2}")
    print()
    print("Open both URLs in your browser to compare the two versions.")
    print("The mesh/catalog version will be displayed in the status text at top-left.")
    print()
    print("Press Ctrl+C to stop both viewers...")
    print()
    
    # Monitor both processes
    try:
        while True:
            time.sleep(0.1)
            if proc_v1.poll() is not None:
                print("Viewer 1 exited")
                proc_v2.terminate()
                break
            if proc_v2.poll() is not None:
                print("Viewer 2 exited")
                proc_v1.terminate()
                break
    except KeyboardInterrupt:
        print("\n\nTerminating viewers...")
        proc_v1.terminate()
        proc_v2.terminate()
        
        # Wait for them to finish
        try:
            proc_v1.wait(timeout=5)
            proc_v2.wait(timeout=5)
        except subprocess.TimeoutExpired:
            print("Forcing termination...")
            proc_v1.kill()
            proc_v2.kill()
        
        print("Viewers stopped.")


if __name__ == "__main__":
    main()
