from src.ingest.converters import Scalar
from src.ingest.utils import compute_machine_hash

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
