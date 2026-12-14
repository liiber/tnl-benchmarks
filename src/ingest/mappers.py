"""Mapping of raw benchmark metadata onto database model fields."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from src.ingest.converters import (
    Scalar,
    convert_int_to_optional_bool,
    convert_to_optional_float,
    convert_to_optional_int,
    convert_to_optional_str,
)
from src.types import MachineHash


@dataclass(frozen=True, slots=True)
class MachineInfo:
    cpu_cache_sizes: str | None
    cpu_cores: int | None
    cpu_max_frequency: int | None
    cpu_model_name: str | None
    cpu_threads_per_core: int | None
    gpu_name: str | None
    gpu_cuda_cores: int | None
    gpu_architecture: float | None
    gpu_clock_rate_mhz: float | None
    gpu_global_memory_gb: float | None
    gpu_memory_ecc_enabled: bool | None
    gpu_memory_clock_rate_mhz: float | None
    openmp_enabled: bool
    openmp_threads: int | None
    architecture: str | None
    host_name: str | None
    system: str | None
    system_release: str | None

    @property
    def machine_hash(self) -> MachineHash:
        # Must stay identical to _machine_hash in alembic/versions/0002_lossless_values.py.
        identity = [
            self.cpu_model_name,
            self.cpu_cores,
            self.gpu_name,
            self.gpu_cuda_cores,
            self.host_name,
        ]
        return MachineHash(hashlib.sha256(json.dumps(identity).encode()).hexdigest())


def _rounded(value: float | None) -> int | None:
    return None if value is None else round(value)


def parse_machine_info(metadata: Mapping[str, Scalar]) -> MachineInfo:
    """Map a parsed ``.metadata.json`` dict onto ``BenchmarkMachine`` column values.

    Hardware/system attributes are stored by TNL under human-readable keys (e.g.
    ``"CPU model name"``). This normalizes them into the column names and types used
    by the ORM model, applying the same conversions as the rest of the ingest pipeline.
    """
    return MachineInfo(
        cpu_cache_sizes=convert_to_optional_str(
            metadata.get("CPU cache sizes (L1d, L1i, L2, L3) (kiB)")
        ),
        cpu_cores=convert_to_optional_int(metadata.get("CPU cores")),
        cpu_max_frequency=_rounded(
            convert_to_optional_float(metadata.get("CPU max frequency (MHz)"))
        ),
        cpu_model_name=convert_to_optional_str(metadata.get("CPU model name")),
        cpu_threads_per_core=convert_to_optional_int(
            metadata.get("CPU threads per core")
        ),
        gpu_name=convert_to_optional_str(metadata.get("GPU name")),
        gpu_cuda_cores=convert_to_optional_int(metadata.get("GPU CUDA cores")),
        gpu_architecture=convert_to_optional_float(metadata.get("GPU architecture")),
        gpu_clock_rate_mhz=convert_to_optional_float(
            metadata.get("GPU clock rate (MHz)")
        ),
        gpu_global_memory_gb=convert_to_optional_float(
            metadata.get("GPU global memory (GB)")
        ),
        gpu_memory_ecc_enabled=convert_int_to_optional_bool(
            metadata.get("GPU memory ECC enabled")
        ),
        gpu_memory_clock_rate_mhz=convert_to_optional_float(
            metadata.get("GPU memory clock rate (MHz)")
        ),
        openmp_enabled=metadata.get("OpenMP enabled", "no") == "yes",
        openmp_threads=convert_to_optional_int(metadata.get("OpenMP threads")),
        architecture=convert_to_optional_str(metadata.get("architecture")),
        host_name=convert_to_optional_str(metadata.get("host name")),
        system=convert_to_optional_str(metadata.get("system")),
        system_release=convert_to_optional_str(metadata.get("system release")),
    )
