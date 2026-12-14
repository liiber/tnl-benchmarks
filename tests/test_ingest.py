import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import src.ingest.ingest as ing
from src.environment import ENV, Environment
from src.ingest.runner_config import (
    RunnerBenchmark,
    RunnerCommon,
    RunnerConfig,
    load_runner_config,
)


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
    def test_each_benchmark_runs_through_the_tnl_runner(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-blas")
        _make_binary(bin_dir, "tnl-benchmark-blas-cuda")
        runner = FakeRunner()
        monkeypatch.setattr(ing, "run_command", runner)

        outputs = list(ing.run_benchmarks())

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

        next(ing.run_benchmarks())

        assert len(runner.calls) == 1

    def test_output_of_an_earlier_run_is_not_reported_as_a_new_run(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-foo")
        _make_output(bin_dir, "tnl-benchmark-foo")
        monkeypatch.setattr(ing, "run_command", FakeRunner(writes_output=False))

        outputs = list(ing.run_benchmarks())

        assert outputs == []
        assert not (bin_dir / "tnl-benchmark-foo.log").exists()

    def test_only_executables_are_benchmarks(
        self, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-foo")
        (bin_dir / "tnl-benchmark-foo-README.md").write_text("not a benchmark")
        runner = FakeRunner()
        monkeypatch.setattr(ing, "run_command", runner)

        list(ing.run_benchmarks())

        assert [name for name, _ in runner.calls] == ["foo"]

    def test_raw_output_and_runner_config_are_archived(
        self, bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-blas")
        monkeypatch.setattr(ing, "run_command", FakeRunner())
        archive_dir = tmp_path / "archive"

        list(ing.run_benchmarks(archive_dir=archive_dir))

        assert sorted(path.name for path in archive_dir.iterdir()) == [
            "tnl-benchmark-blas.log",
            "tnl-benchmark-blas.metadata.json",
            "tnl-benchmark-blas.runner-config.json",
            "tnl-benchmark-blas.times.json",
        ]
        runner_config = json.loads(
            (archive_dir / "tnl-benchmark-blas.runner-config.json").read_text()
        )
        assert runner_config["benchmarks"]["blas"]["params"]["precision"] == "double"
        times = json.loads((archive_dir / "tnl-benchmark-blas.times.json").read_text())
        assert times["duration"] >= 0

    def test_archived_outputs_are_read_back_as_measured(
        self, bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_binary(bin_dir, "tnl-benchmark-blas")
        monkeypatch.setattr(ing, "run_command", FakeRunner())
        archive_dir = tmp_path / "archive"
        archive_dir.mkdir()
        (archive_dir / ing.ARCHIVE_RUN_INFO_FILE).write_text(
            json.dumps({"tnl_commit": "abc123"})
        )

        [measured] = ing.run_benchmarks(archive_dir=archive_dir)
        commit_hash, [loaded] = ing.load_archive(archive_dir)

        assert commit_hash == "abc123"
        assert loaded.benchmark_name == measured.benchmark_name
        assert (loaded.start_time, loaded.end_time, loaded.duration) == (
            measured.start_time,
            measured.end_time,
            measured.duration,
        )
        assert Path(loaded.log_path).read_text() == Path(measured.log_path).read_text()
        assert Path(loaded.log_path).parent == archive_dir


class TestBenchmarkSelection:
    @pytest.fixture(autouse=True)
    def _binaries(self, bin_dir: Path) -> None:
        for name in ["blas", "blas-cuda", "sort", "sort-cuda"]:
            _make_binary(bin_dir, f"tnl-benchmark-{name}")

    def test_everything_runs_by_default(self) -> None:
        assert ing._discover_benchmark_binaries() == [
            "tnl-benchmark-blas",
            "tnl-benchmark-blas-cuda",
            "tnl-benchmark-sort",
            "tnl-benchmark-sort-cuda",
        ]

    def test_include_and_exclude_globs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ENV, "TNL_BENCHMARK_INCLUDE", ["*-cuda"])
        monkeypatch.setattr(ENV, "TNL_BENCHMARK_EXCLUDE", ["sort*"])

        assert ing._discover_benchmark_binaries() == ["tnl-benchmark-blas-cuda"]

    def test_patterns_are_read_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TNL_BENCHMARK_INCLUDE", '["blas*", "sort"]')

        assert Environment().TNL_BENCHMARK_INCLUDE == ["blas*", "sort"]


class TestBenchmarkConfig:
    def test_missing_config_file_fails_loudly(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        with pytest.raises(FileNotFoundError):
            ing._load_benchmark_config()

    def test_project_config_is_valid(self) -> None:
        config = ing._load_benchmark_config()

        assert config.benchmarks["blas"].params == {
            "precision": "double",
            "min-size": 100000,
            "max-size": 10000000,
        }

    def test_typo_in_the_config_is_rejected(self, tmp_path: Path) -> None:
        config_path = tmp_path / "benchmarks.toml"
        config_path.write_text("[benchmarks.blas]\nparms = { precision = 'double' }\n")

        with pytest.raises(ValidationError):
            load_runner_config(str(config_path))

    def test_single_benchmark_config_keeps_params_and_sets_the_log_file(self) -> None:
        base = RunnerConfig(
            common=RunnerCommon(loops=5),
            benchmarks={
                "sort": RunnerBenchmark(params={"size": 1024}),
                "blas": RunnerBenchmark(params={"precision": "double"}),
            },
        )

        config = base.for_single_benchmark(
            "sort", "/build/bin", "/logs/tnl-benchmark-sort.log"
        )

        assert config.to_runner_json() == {
            "common": {"bin_dir": "/build/bin", "output_mode": "overwrite", "loops": 5},
            "benchmarks": {
                "sort": {
                    "params": {"size": 1024},
                    "log_file": "/logs/tnl-benchmark-sort.log",
                }
            },
        }
