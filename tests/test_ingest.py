import json
from pathlib import Path

import pytest

import src.ingest.ingest as ing


def _make_output(dir_path: Path, name: str) -> None:
    (dir_path / name).write_text("")  # fake benchmark binary
    (dir_path / f"{name}.log").write_text(
        json.dumps({"operation": "x", "time": "1.0", "loops": "1"})
    )
    (dir_path / f"{name}.metadata.json").write_text("{}")


class TestRunBenchmarks:
    def test_no_execute_collects_without_running(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_output(tmp_path, "tnl-benchmark-foo")
        monkeypatch.setattr(ing, "TNL_BENCHMARKS_BUILD_OUTPUT_DIR", str(tmp_path))
        calls: list[tuple[list[str]]] = []
        monkeypatch.setattr(ing, "run_command", lambda *a, **k: calls.append(a))

        (output,) = ing.run_benchmarks(execute=False)

        assert output.benchmark_name == "tnl-benchmark-foo"
        assert output.duration is None
        assert calls == []  # binaries must NOT be executed in no-rebuild mode

    def test_execute_runs_binaries_with_own_timing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_output(tmp_path, "tnl-benchmark-foo")
        _make_output(tmp_path, "tnl-benchmark-bar")
        monkeypatch.setattr(ing, "TNL_BENCHMARKS_BUILD_OUTPUT_DIR", str(tmp_path))
        calls: list[tuple[list[str]]] = []
        monkeypatch.setattr(ing, "run_command", lambda *a, **k: calls.append(a))

        outputs = list(ing.run_benchmarks(execute=True))

        assert [o.benchmark_name for o in outputs] == [
            "tnl-benchmark-bar",
            "tnl-benchmark-foo",
        ]
        assert len(calls) == 2  # each binary executed exactly once
        assert all(o.duration is not None for o in outputs)

    def test_outputs_are_yielded_before_the_next_benchmark_runs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_output(tmp_path, "tnl-benchmark-bar")
        _make_output(tmp_path, "tnl-benchmark-foo")
        monkeypatch.setattr(ing, "TNL_BENCHMARKS_BUILD_OUTPUT_DIR", str(tmp_path))
        calls: list[tuple[list[str]]] = []
        monkeypatch.setattr(ing, "run_command", lambda *a, **k: calls.append(a))

        next(ing.run_benchmarks(execute=True))

        assert len(calls) == 1


class TestBenchmarkArgs:
    def test_missing_args_file_fails_loudly(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        with pytest.raises(FileNotFoundError):
            ing._load_benchmark_args()

    def test_relative_paths_are_resolved_against_the_project(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / ing.BENCHMARK_ARGS_FILE).write_text(
            json.dumps({"tnl-benchmark-graphs-bfs": "--input-file ./static/m.mtx"})
        )
        monkeypatch.chdir(tmp_path)

        args = ing._load_benchmark_args()

        assert args["tnl-benchmark-graphs-bfs"] == [
            "--input-file",
            str(tmp_path / "static" / "m.mtx"),
        ]
