"""Initial schema

Revision ID: 0001
Revises:
Create Date: 2026-06-16

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "benchmark",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("benchmark_name", sa.String(length=255), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("benchmark_name"),
    )
    op.create_table(
        "benchmark_machine",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("machine_hash", sa.String(length=128), nullable=False),
        sa.Column("cpu_cache_sizes", sa.String(length=255), nullable=True),
        sa.Column("cpu_cores", sa.Integer(), nullable=False),
        sa.Column("cpu_max_frequency", sa.Integer(), nullable=False),
        sa.Column("cpu_model_name", sa.String(length=255), nullable=True),
        sa.Column("cpu_threads_per_core", sa.Integer(), nullable=False),
        sa.Column("gpu_cuda_cores", sa.Integer(), nullable=True),
        sa.Column("gpu_architecture", sa.Float(), nullable=True),
        sa.Column("gpu_clock_rate_mhz", sa.Float(), nullable=True),
        sa.Column("gpu_global_memory_gb", sa.Float(), nullable=True),
        sa.Column("gpu_memory_ecc_enabled", sa.Boolean(), nullable=True),
        sa.Column("gpu_memory_clock_rate_mhz", sa.Float(), nullable=True),
        sa.Column("gpu_name", sa.String(length=255), nullable=True),
        sa.Column("openmp_enabled", sa.Boolean(), nullable=False),
        sa.Column("openmp_threads", sa.Integer(), nullable=False),
        sa.Column("architecture", sa.String(length=255), nullable=True),
        sa.Column("host_name", sa.String(length=255), nullable=True),
        sa.Column("system", sa.String(length=255), nullable=True),
        sa.Column("system_release", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("machine_hash"),
    )
    op.create_table(
        "benchmark_operation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("benchmark_id", sa.Integer(), nullable=False),
        sa.Column("operation_name", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(
            ["benchmark_id"],
            ["benchmark.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "benchmark_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_hash", sa.String(length=128), nullable=False),
        sa.Column("benchmark_id", sa.Integer(), nullable=False),
        sa.Column("machine_id", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.TIMESTAMP(), nullable=False),
        sa.Column("end_time", sa.TIMESTAMP(), nullable=False),
        sa.Column("duration", sa.Float(), nullable=False),
        sa.Column("source_url", sa.String(), nullable=False),
        sa.Column("source_version", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["benchmark_id"],
            ["benchmark.id"],
        ),
        sa.ForeignKeyConstraint(
            ["machine_id"],
            ["benchmark_machine.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_hash"),
    )
    op.create_table(
        "benchmark_result",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("operation_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("time", sa.Float(), nullable=False),
        sa.Column("time_median", sa.Float(), nullable=True),
        sa.Column("stddev", sa.Float(), nullable=False),
        sa.Column("stddev_time", sa.Float(), nullable=False),
        sa.Column("loops", sa.Integer(), nullable=False),
        sa.Column("bandwidth", sa.Float(), nullable=True),
        sa.Column("cpu_cycles", sa.Float(), nullable=True),
        sa.Column("cpu_cycles_median", sa.Float(), nullable=True),
        sa.Column("cpu_cycles_stddev", sa.Float(), nullable=True),
        sa.Column("cpu_cycles_per_operation", sa.Float(), nullable=True),
        sa.Column("ops_per_loop", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["benchmark_operation.id"],
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["benchmark_run.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_benchmark_results_operation_id",
        "benchmark_result",
        ["operation_id"],
        unique=False,
    )
    op.create_index(
        "ix_benchmark_results_run_id", "benchmark_result", ["run_id"], unique=False
    )
    op.create_table(
        "regression_baseline",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("benchmark_name", sa.String(length=255), nullable=False),
        sa.Column("baseline_run_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["baseline_run_id"],
            ["benchmark_run.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("benchmark_name"),
    )
    op.create_table(
        "benchmark_result_metadata",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("result_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("value", sa.String(length=1024), nullable=True),
        sa.ForeignKeyConstraint(
            ["result_id"],
            ["benchmark_result.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "result_id", "key", name="uq_benchmark_result_metadata_result_key"
        ),
    )
    op.create_index(
        "ix_benchmark_result_metadata_result_id",
        "benchmark_result_metadata",
        ["result_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_benchmark_result_metadata_result_id", table_name="benchmark_result_metadata"
    )
    op.drop_table("benchmark_result_metadata")
    op.drop_table("regression_baseline")
    op.drop_index("ix_benchmark_results_run_id", table_name="benchmark_result")
    op.drop_index("ix_benchmark_results_operation_id", table_name="benchmark_result")
    op.drop_table("benchmark_result")
    op.drop_table("benchmark_run")
    op.drop_table("benchmark_operation")
    op.drop_table("benchmark_machine")
    op.drop_table("benchmark")
