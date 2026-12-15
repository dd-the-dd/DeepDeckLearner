from __future__ import annotations

import subprocess
import sys
import textwrap

import psutil
import pytest

# The parent binds a child that starts a grandchild, prints both PIDs, then dies abruptly:
# no finally, no atexit, like a session killed from outside.
PARENT = textwrap.dedent(
    """
    import os, subprocess, sys
    from deepdeck_learner.job_objects import popen_bound_to_this_process
    child = popen_bound_to_this_process(
        [sys.executable, "-c",
         "import subprocess, sys, time;"
         "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']);"
         "print(g.pid, flush=True); time.sleep(120)"],
        stdout=subprocess.PIPE, text=True,
    )
    grandchild = child.stdout.readline().strip()
    print(child.pid, grandchild, flush=True)
    sys.stdin.readline()
    os._exit(3)
    """
)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows kill-on-close job objects")
def test_a_bound_child_tree_dies_when_its_parent_exits_abruptly() -> None:
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert parent.stdout is not None and parent.stdin is not None
    child_pid, grandchild_pid = (int(pid) for pid in parent.stdout.readline().split())
    tree = [psutil.Process(child_pid), psutil.Process(grandchild_pid)]
    try:
        assert all(process.is_running() for process in tree)
        parent.stdin.write("go\n")
        parent.stdin.flush()
        assert parent.wait(timeout=30) == 3
        _, alive = psutil.wait_procs(tree, timeout=30)
        assert not alive
    finally:
        for process in tree:
            if process.is_running():
                process.kill()
