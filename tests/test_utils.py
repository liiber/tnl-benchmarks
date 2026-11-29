import os
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest

from src.ingest.mappers import parse_machine_info
from src.ingest.utils import compute_run_hash, run_command
from src.types import CommitHash, MachineHash

COMMIT = CommitHash("c0ffee")
MACHINE = MachineHash("m")


class TestMachineHash:
    def test_identical_hardware_on_different_hosts_differs(self) -> None:
        gp7 = parse_machine_info(
            {
                "CPU model name": "Intel Core i9-9900KF",
                "CPU cores": "8",
                "GPU name": "NVIDIA GeForce RTX 5060 Ti",
                "GPU CUDA cores": "4608",
                "host name": "gp7",
            }
        )
        gp8 = replace(gp7, host_name="gp8")
        assert gp7.machine_hash != gp8.machine_hash


class TestRunHash:
    def test_reingesting_the_same_log_gives_the_same_hash(self, tmp_path: Path) -> None:
        log = tmp_path / "a.log"
        log.write_text('{"time": "1.0"}')
        first = compute_run_hash(COMMIT, MACHINE, "tnl-benchmark-blas", [str(log)])
        second = compute_run_hash(COMMIT, MACHINE, "tnl-benchmark-blas", [str(log)])
        assert first == second

    def test_rerunning_the_same_commit_gives_a_new_hash(self, tmp_path: Path) -> None:
        first_log = tmp_path / "first.log"
        first_log.write_text('{"time": "1.0"}')
        second_log = tmp_path / "second.log"
        second_log.write_text('{"time": "1.1"}')
        assert compute_run_hash(
            COMMIT, MACHINE, "tnl-benchmark-blas", [str(first_log)]
        ) != compute_run_hash(COMMIT, MACHINE, "tnl-benchmark-blas", [str(second_log)])


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class TestRunCommand:
    def test_failing_command_raises(self) -> None:
        with pytest.raises(subprocess.CalledProcessError):
            run_command(["sh", "-c", "exit 3"])

    def test_timeout_stops_the_whole_process_tree(self, tmp_path: Path) -> None:
        pid_file = tmp_path / "grandchild.pid"
        script = f"sleep 30 & echo $! > {pid_file}; wait"

        with pytest.raises(subprocess.TimeoutExpired):
            run_command(["sh", "-c", script], timeout=1)

        grandchild_pid = int(pid_file.read_text())
        deadline = time.monotonic() + 5
        while _is_running(grandchild_pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _is_running(grandchild_pid)
