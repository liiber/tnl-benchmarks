import tomllib
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

type ParamScalar = str | int | float | bool
type ParamValue = ParamScalar | list[ParamScalar]


class _RunnerModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunnerCommon(_RunnerModel):
    bin_dir: str | None = None
    benchmark_prefix: str | None = None
    output_mode: Literal["append", "overwrite"] | None = None
    verbose: int | None = Field(default=None, ge=0)
    loops: int | None = Field(default=None, ge=1)
    params: dict[str, ParamValue] | None = None
    env: dict[str, str] | None = None


class RunnerBenchmark(_RunnerModel):
    executable: str | None = None
    log_file: str | None = None
    command_prefix: str | None = None
    params: dict[str, ParamValue] | None = None
    env: dict[str, str] | None = None


class RunnerConfig(_RunnerModel):
    common: RunnerCommon = RunnerCommon()
    benchmarks: dict[str, RunnerBenchmark] = Field(default_factory=dict)

    def for_single_benchmark(
        self, runner_name: str, bin_dir: str, log_path: str
    ) -> RunnerConfig:
        # Only the selected benchmark's entry: the runner warns about every configured
        # benchmark that was not built, even when it runs just one of them.
        benchmark = self.benchmarks.get(runner_name, RunnerBenchmark())
        return RunnerConfig(
            common=self.common.model_copy(
                update={"bin_dir": bin_dir, "output_mode": "overwrite"}
            ),
            benchmarks={
                runner_name: benchmark.model_copy(update={"log_file": log_path})
            },
        )

    def to_runner_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


def load_runner_config(path: str) -> RunnerConfig:
    with open(path, "rb") as config_file:
        return RunnerConfig.model_validate(tomllib.load(config_file))
