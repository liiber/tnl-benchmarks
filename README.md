# TNL Benchmarks

A system for automated execution, storage, and regression analysis of [TNL](https://gitlab.com/tnl-project/tnl) benchmarks.

## How it works

1. **Ingest** — clones/updates the TNL repository, builds benchmarks via `just`, runs each benchmark through TNL's own runner (`src/Tools/tnl-run-benchmarks.py`), parses its results and stores them in PostgreSQL before the next benchmark starts.
2. **API** — FastAPI service for querying results, managing regression baselines, and triggering ingest remotely.

## Benchmark configuration

Benchmark parameters live in `benchmarks.toml`, in the format of TNL's runner
(see `src/Benchmarks/benchmarks.example.toml` in TNL). Benchmarks are named by their
executable without the `tnl-benchmark-` prefix, and every backend is a separate
executable: `blas` runs on the host, `blas-cuda` on the GPU. Benchmarks that are built
but not listed run with TNL's defaults.

The ingest sets `common.bin_dir`, `common.output_mode` and each benchmark's `log_file`
itself. Relative paths in `params` (e.g. `./static/...`) are resolved against this
project.

## Environment setup

To run the project, the `.env` must be configured.
Here is `.env` file setup

```
# ----------------------------
# Database credentials
# ----------------------------
DB_USER=YOUR_DATABASE_USER
DB_PASSWORD=YOUR_DATABASE_PASSWORD
DB_NAME=YOUR_DATABASE_NAME
DB_HOST=YOUR_DATABASE_HOST
DB_PORT=YOUR_DATABASE_PORT

# ----------------------------
# Runtime settings
# ----------------------------
API_PORT=YOUR_API_PORT
INGEST_TRIGGER_TOKEN=YOUR_INGEST_TRIGGER_TOKEN
LOG_LEVEL=INFO                                      # DEBUG for troubleshooting

# ----------------------------
# TNL settings
# ----------------------------
TNL_REPO_URL=https://gitlab.com/tnl-project/tnl.git # TNL git repository URL
WORKSPACE_PATH=/workspace                           # your may differ
TNL_USE_CUDA=ON                                     # ON / OFF
TNL_USE_HIP=OFF                                     # ON / OFF
TNL_USE_MPI=OFF                                     # ON / OFF
TNL_USE_OPENMP=ON                                   # ON / OFF
TNL_CMAKE_BUILD_TYPE=Release

# Build only specific benchmark(s). Use "benchmarks" to build all.
TNL_BUILD_TARGET=benchmarks

# Which benchmarks to run: glob patterns over names without the "tnl-benchmark-"
# prefix, e.g. ["blas*", "*-cuda"]. Matched like the runner's --include / --exclude.
TNL_BENCHMARK_INCLUDE=["*"]
TNL_BENCHMARK_EXCLUDE=[]

# Stop a benchmark (the runner and everything it started) after this many seconds
# (empty = no timeout).
TNL_BENCHMARK_TIMEOUT_SECONDS=3600
```

## Logs, raw output and diagnostics

- Every ingest run logs to stderr and to `<WORKSPACE_PATH>/logs/ingest-<UTC time>.log`.
  `LOG_LEVEL=DEBUG` in `.env` adds the runner commands and configs, hashes and row
  counts; the default `INFO` shows the main steps only.
- The raw output of every executed benchmark (`.log`, `.metadata.json` and the runner
  config it ran with) is kept in `<WORKSPACE_PATH>/archive/<UTC time>-<TNL commit>/`,
  so that runs can be parsed again after the parser or the schema changes.
- `python -m src.scripts.diagnose` (inside a container) prints versions, settings
  (secrets hidden), the TNL checkout, the selected benchmarks, GPU and load, the
  migration state, row counts, the latest runs and log files — paste it into a bug
  report.

## Tests

```bash
uv run pytest                                  # unit tests; integration tests are skipped
docker compose -f compose.test.yaml up -d      # throwaway PostgreSQL on port 5433
DB_PORT=5433 uv run pytest                     # unit + integration tests
docker compose -f compose.test.yaml down
```

The integration tests (`tests/integration`) run the migrations, the ingest and the API
against a real PostgreSQL and recreate the schema for every test. Without a reachable
database they are skipped locally; in CI they run in their own job and must pass.
