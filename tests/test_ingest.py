import json
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

import src.ingest.ingest as ing

# Keys accepted by TNL's runner (CommonConfig and BenchmarkConfig in
# src/Tools/tnl-run-benchmarks.py); it rejects any other key.
RUNNER_COMMON_KEYS = {
    "bin_dir",
    "benchmark_prefix",
    "output_mode",
    "verbose",
    "loops",
    "params",
    "env",
}
RUNNER_BENCHMARK_KEYS = {"executable", "log_file", "command_prefix", "params", "env"}


def _make_binary(dir_path: Path, name: str) -> None:
    binary = dir_path / name
    binary.write_text("")
    binary.chmod(0o755)


def _make_output(dir_path: Path, name: str) -> None:
    (dir_path / f"{name}.log").write_text(
        json.dumps({"operation": "x", "time": "1.0", "loops": "1"})
    )
    (dir_path / f"{name}.metadata.json").write_text("{}")


def _runner_config_from(cmd: Sequence[str]) -> dict[str, Any]:
    config_path = cmd[cmd.index("--config") + 1]
    with open(config_path) as config_file:
        config: dict[str, Any] = json.load(config_file)
    return config


class FakeRunner:
    """Stands in for run_command: records each TNL runner call and writes the
    benchmark's output where the generated config tells it to."""

    def __init__(self, writes_output: bool = True) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.writes_output = writes_output

    def __call__(self, cmd: Sequence[str], **_kwargs: object) -> None:
        name = cmd[cmd.index("--benchmark") + 1]
        config = _runner_config_from(cmd)
        self.calls.append((name, config))
        if self.writes_output:
            log_path = Path(config["benchmarks"][name]["log_file"])
            _make_output(log_path.parent, log_path.stem)


@pytest.fixture
def bin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "bin"
    directory.mkdir()
    monkeypatch.setattr(ing, "TNL_BENCHMARKS_BUILD_OUTPUT_DIR", str(directory))
    return directory


class TestRunBenchmarks:
    def test_no_execute_collects_without_running(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-foo")
        _make_output(bin_dir, "tnl-benchmark-foo")
        runner = FakeRunner()
        monkeypatch.setattr(ing, "run_command", runner)

        (output,) = ing.run_benchmarks(execute=False)

        assert output.benchmark_name == "tnl-benchmark-foo"
        assert output.duration is None
        assert runner.calls == []  # binaries must NOT be executed in no-rebuild mode

    def test_each_benchmark_runs_through_the_tnl_runner(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-blas")
        _make_binary(bin_dir, "tnl-benchmark-blas-cuda")
        runner = FakeRunner()
        monkeypatch.setattr(ing, "run_command", runner)

        outputs = list(ing.run_benchmarks(execute=True))

        assert [name for name, _ in runner.calls] == ["blas", "blas-cuda"]
        assert [o.benchmark_name for o in outputs] == [
            "tnl-benchmark-blas",
            "tnl-benchmark-blas-cuda",
        ]
        assert all(o.duration is not None for o in outputs)
        _, config = runner.calls[0]
        assert config["common"]["bin_dir"] == str(bin_dir)
        assert config["common"]["output_mode"] == "overwrite"
        assert config["benchmarks"]["blas"]["log_file"] == str(
            bin_dir / "tnl-benchmark-blas.log"
        )
        assert config["benchmarks"]["blas"]["params"]["precision"] == "double"

    def test_outputs_are_yielded_before_the_next_benchmark_runs(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-bar")
        _make_binary(bin_dir, "tnl-benchmark-foo")
        runner = FakeRunner()
        monkeypatch.setattr(ing, "run_command", runner)

        next(ing.run_benchmarks(execute=True))

        assert len(runner.calls) == 1

    def test_output_of_an_earlier_run_is_not_reported_as_a_new_run(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-foo")
        _make_output(bin_dir, "tnl-benchmark-foo")
        monkeypatch.setattr(ing, "run_command", FakeRunner(writes_output=False))

        outputs = list(ing.run_benchmarks(execute=True))

        assert outputs == []
        assert not (bin_dir / "tnl-benchmark-foo.log").exists()

    def test_only_executables_are_benchmarks(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-foo")
        (bin_dir / "tnl-benchmark-foo-README.md").write_text("not a benchmark")
        runner = FakeRunner()
        monkeypatch.setattr(ing, "run_command", runner)

        list(ing.run_benchmarks(execute=True))

        assert [name for name, _ in runner.calls] == ["foo"]


class TestBenchmarkConfig:
    def test_missing_config_file_fails_loudly(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        with pytest.raises(FileNotFoundError):
            ing._load_benchmark_config()

    def test_runner_config_keeps_params_and_sets_the_log_file(self) -> None:
        base: Mapping[str, Any] = {
            "common": {"loops": 5},
            "benchmarks": {
                "sort": {"params": {"size": 1024}},
                "blas": {"params": {"precision": "double"}},
            },
        }

        config = ing._runner_config(base, "sort", "/logs/tnl-benchmark-sort.log")

        assert config["common"]["loops"] == 5
        assert config["benchmarks"] == {
            "sort": {
                "params": {"size": 1024},
                "log_file": "/logs/tnl-benchmark-sort.log",
            }
        }

    def test_project_config_matches_the_runner_schema(self) -> None:
        with open(ing.BENCHMARK_CONFIG_FILE, "rb") as config_file:
            config = tomllib.load(config_file)

        assert set(config) <= {"common", "benchmarks"}
        assert set(config["common"]) <= RUNNER_COMMON_KEYS
        for name, benchmark in config["benchmarks"].items():
            assert set(benchmark) <= RUNNER_BENCHMARK_KEYS, name
