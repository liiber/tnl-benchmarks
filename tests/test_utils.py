from pathlib import Path

from src.ingest.converters import Scalar
from src.ingest.utils import compute_machine_hash, compute_run_hash

MACHINE: dict[str, Scalar] = {
    "cpu_model_name": "Intel Core i9-9900KF",
    "cpu_cores": 8,
    "gpu_name": "NVIDIA GeForce RTX 5060 Ti",
    "gpu_cuda_cores": 4608,
    "host_name": "gp7",
}


class TestMachineHash:
    def test_identical_hardware_on_different_hosts_differs(self) -> None:
        other_node = {**MACHINE, "host_name": "gp8"}
        assert compute_machine_hash(MACHINE) != compute_machine_hash(other_node)


class TestRunHash:
    def test_reingesting_the_same_log_gives_the_same_hash(self, tmp_path: Path) -> None:
        log = tmp_path / "a.log"
        log.write_text('{"time": "1.0"}')
        first = compute_run_hash("c0ffee", "m", "tnl-benchmark-blas", [str(log)])
        second = compute_run_hash("c0ffee", "m", "tnl-benchmark-blas", [str(log)])
        assert first == second

    def test_rerunning_the_same_commit_gives_a_new_hash(self, tmp_path: Path) -> None:
        first_log = tmp_path / "first.log"
        first_log.write_text('{"time": "1.0"}')
        second_log = tmp_path / "second.log"
        second_log.write_text('{"time": "1.1"}')
        assert compute_run_hash(
            "c0ffee", "m", "tnl-benchmark-blas", [str(first_log)]
        ) != compute_run_hash("c0ffee", "m", "tnl-benchmark-blas", [str(second_log)])
