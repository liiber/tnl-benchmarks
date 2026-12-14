from dataclasses import fields

from src.ingest.mappers import MachineInfo, parse_machine_info
from src.models.benchmarks import BenchmarkMachine

CPU_METADATA = {
    "CPU model name": "Intel Core i7-9700K",
    "CPU cores": "8",
    "CPU max frequency (MHz)": "3600",
    "CPU threads per core": "1",
    "CPU cache sizes (L1d, L1i, L2, L3) (kiB)": "256, 256, 2048, 12288",
    "GPU name": "N/A",
    "GPU CUDA cores": "N/A",
    "OpenMP enabled": "yes",
    "OpenMP threads": "8",
    "host name": "gp7",
    "system": "Linux",
    "system release": "5.15.0",
    "architecture": "x86_64",
}


class TestParseMachineInfo:
    def test_maps_cpu_fields(self) -> None:
        info = parse_machine_info(CPU_METADATA)
        assert info.cpu_model_name == "Intel Core i7-9700K"
        assert info.cpu_cores == 8
        assert info.cpu_max_frequency == 3600
        assert info.cpu_threads_per_core == 1

    def test_fractional_cpu_frequency_is_rounded(self) -> None:
        # AMD CPUs report e.g. "5756.452000" MHz.
        info = parse_machine_info(
            {**CPU_METADATA, "CPU max frequency (MHz)": "5756.452000"}
        )
        assert info.cpu_max_frequency == 5756

    def test_maps_system_fields(self) -> None:
        info = parse_machine_info(CPU_METADATA)
        assert info.host_name == "gp7"
        assert info.system == "Linux"
        assert info.system_release == "5.15.0"
        assert info.architecture == "x86_64"

    def test_openmp_enabled_parsed_as_bool(self) -> None:
        assert parse_machine_info(CPU_METADATA).openmp_enabled is True
        assert parse_machine_info({"OpenMP enabled": "no"}).openmp_enabled is False
        assert parse_machine_info({}).openmp_enabled is False

    def test_na_gpu_fields_normalized_to_none(self) -> None:
        info = parse_machine_info(CPU_METADATA)
        assert info.gpu_name is None
        assert info.gpu_cuda_cores is None

    def test_absent_numeric_fields_are_none_not_zero(self) -> None:
        info = parse_machine_info({})
        assert info.cpu_cores is None
        assert info.cpu_max_frequency is None
        assert info.cpu_threads_per_core is None
        assert info.openmp_threads is None

    def test_covers_every_machine_column(self) -> None:
        model_columns = {column.name for column in BenchmarkMachine.__table__.columns}
        info_fields = {field.name for field in fields(MachineInfo)}
        assert info_fields == model_columns - {"id", "machine_hash"}
