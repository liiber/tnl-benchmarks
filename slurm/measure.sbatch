#!/bin/bash
# Builds TNL and runs the benchmarks on a whole compute node, nobody else's jobs on it.
# The raw output goes to the archive on gp7's disk (NFS); the compute node cannot
# reach the database, so the archive is stored in it later, on gp7.
#
# Submit from gp7:  mkdir -p ~/tnl-workspace/logs && sbatch slurm/measure.sbatch
#
#SBATCH --job-name=tnl-benchmarks
#SBATCH --partition=gp_blackwell
#SBATCH --nodelist=gp15
#SBATCH --exclusive
#SBATCH --cpus-per-task=32
#SBATCH --mem=0
#SBATCH --gres=gpu:1
#SBATCH --time=12:00:00
#SBATCH --output=/mnt/gp7/fesenval/tnl-workspace/logs/slurm-%j.log

set -euo pipefail

# gp7's home is mounted under /mnt/gp7 on compute nodes; /home/<user> does not exist.
GP7_HOME=/mnt/gp7/fesenval
export HOME="$GP7_HOME"
export WORKSPACE_PATH="$GP7_HOME/tnl-workspace"
# Outside the project: the containers on gp7 bind-mount it and must not see this venv.
export UV_PROJECT_ENVIRONMENT="$GP7_HOME/.venvs/tnl-benchmarks-gp15"
export PATH="/opt/cuda/bin:$PATH"
export CCCL_DIR=/opt/cuda/targets/x86_64-linux/lib/cmake/cccl
# One thread per physical core (16 cores, 32 hyperthreads), the same every night.
export OMP_NUM_THREADS=16
# Whatever the .env on gp7 selects for its own runs, measure everything here.
export TNL_BENCHMARK_INCLUDE='["*"]'
export TNL_BENCHMARK_EXCLUDE='[]'

cd "$GP7_HOME/tnl-benchmarks"
echo "Job $SLURM_JOB_ID on $(hostname), $(nproc) CPUs"
nvidia-smi --query-gpu=name,driver_version,utilization.gpu,memory.used --format=csv
uv run --frozen --no-dev python -m src.scripts.measure "$@"
