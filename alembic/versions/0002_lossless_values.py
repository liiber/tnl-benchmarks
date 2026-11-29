"""Store missing values as NULL, keep result values out of metadata, host-aware machines

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-01

"""

import hashlib
import json
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of the result-value columns known at the time of this migration;
# must not import application code, which keeps changing.
_EXTRA_VALUE_KEYS = (
    "solved",
    "iterations",
    "residue precond",
    "residue true",
    "error",
    "EOC",
    "iters",
)
_EXTRA_VALUE_KEY_PREFIX = "Diff."

_NULLABLE_COLUMNS = {
    "benchmark_result": ("stddev", "stddev_time", "loops"),
    "benchmark_run": ("duration",),
    "benchmark_machine": (
        "cpu_cores",
        "cpu_max_frequency",
        "cpu_threads_per_core",
        "openmp_threads",
    ),
}
_COLUMN_TYPES = {
    "stddev": sa.Float(),
    "stddev_time": sa.Float(),
    "loops": sa.Integer(),
    "duration": sa.Float(),
    "cpu_cores": sa.Integer(),
    "cpu_max_frequency": sa.Integer(),
    "cpu_threads_per_core": sa.Integer(),
    "openmp_threads": sa.Integer(),
}
_ZERO_MEANT_MISSING = {
    "benchmark_result": ("loops",),
    "benchmark_machine": (
        "cpu_cores",
        "cpu_max_frequency",
        "cpu_threads_per_core",
        "openmp_threads",
    ),
}


# Frozen copy of MachineInfo.machine_hash in src/ingest/mappers.py.
def _machine_hash(
    cpu_model_name: str | None,
    cpu_cores: int | None,
    gpu_name: str | None,
    gpu_cuda_cores: int | None,
    host_name: str | None,
) -> str:
    identity = [cpu_model_name, cpu_cores, gpu_name, gpu_cuda_cores, host_name]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _make_columns_nullable() -> None:
    for table, columns in _NULLABLE_COLUMNS.items():
        for column in columns:
            op.alter_column(
                table, column, existing_type=_COLUMN_TYPES[column], nullable=True
            )


def _move_extra_values_out_of_metadata() -> None:
    extra_key_condition = "(key = ANY(:keys) OR key LIKE :prefix)"
    params = {"keys": list(_EXTRA_VALUE_KEYS), "prefix": f"{_EXTRA_VALUE_KEY_PREFIX}%"}
    op.get_bind().execute(
        sa.text(
            f"""
            UPDATE benchmark_result AS r
            SET extra_values = m.extra
            FROM (
                SELECT result_id, jsonb_object_agg(key, value) AS extra
                FROM benchmark_result_metadata
                WHERE {extra_key_condition}
                GROUP BY result_id
            ) AS m
            WHERE r.id = m.result_id
            """
        ),
        params,
    )
    op.get_bind().execute(
        sa.text(f"DELETE FROM benchmark_result_metadata WHERE {extra_key_condition}"),
        params,
    )


def _rehash_machines() -> None:
    connection = op.get_bind()
    machines = connection.execute(
        sa.text(
            "SELECT id, cpu_model_name, cpu_cores, gpu_name, gpu_cuda_cores, host_name"
            " FROM benchmark_machine"
        )
    ).all()
    new_hashes = {
        machine.id: _machine_hash(
            machine.cpu_model_name,
            machine.cpu_cores,
            machine.gpu_name,
            machine.gpu_cuda_cores,
            machine.host_name,
        )
        for machine in machines
    }
    if len(set(new_hashes.values())) != len(new_hashes):
        raise RuntimeError(
            "Several benchmark_machine rows describe the same machine; merge them first."
        )
    for machine_id, machine_hash in new_hashes.items():
        connection.execute(
            sa.text("UPDATE benchmark_machine SET machine_hash = :hash WHERE id = :id"),
            {"hash": machine_hash, "id": machine_id},
        )


def upgrade() -> None:
    _make_columns_nullable()
    for table, columns in _ZERO_MEANT_MISSING.items():
        for column in columns:
            op.execute(f"UPDATE {table} SET {column} = NULL WHERE {column} = 0")

    op.add_column(
        "benchmark_result",
        sa.Column("cpu_cycles_stddev_relative", sa.Float(), nullable=True),
    )
    op.add_column(
        "benchmark_result",
        sa.Column(
            "extra_values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    _move_extra_values_out_of_metadata()
    _rehash_machines()


def downgrade() -> None:
    raise NotImplementedError(
        "0002 rewrites stored values (zeros to NULL, metadata to extra_values, "
        "machine hashes); restore a backup instead of downgrading."
    )
