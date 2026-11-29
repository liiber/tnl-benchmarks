import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from src.ingest.converters import (
    Scalar,
    convert_to_optional_float,
    convert_to_optional_int,
    normalize_nullable,
)

_METRIC_SOURCE_KEYS = frozenset(
    {
        "time",
        "time_median",
        "time_stddev",
        "stddev",
        "time_stddev/time",
        "stddev/time",
        "loops",
        "bandwidth",
        "cycles",
        "cycles_median",
        "cycles_stddev",
        "cycles/op",
        "cycles_stddev/cycles",
        "ops_per_loop",
        # "speedup" is a derived, run-varying ratio (removed from TNL in 2026). Excluded
        # here so it is not stored as metadata, where it would otherwise become part of
        # the regression composite key and break run matching.
        "speedup",
    }
)

# Result values that some benchmark families append to the standard columns
# (LinearSolvers, Eigen, ODESolvers, DenseMatrices). They vary between runs, so like
# "speedup" they must not end up in metadata, but unlike it they are worth keeping.
_EXTRA_VALUE_KEYS = frozenset(
    {"solved", "iterations", "residue precond", "residue true", "error", "EOC", "iters"}
)
_EXTRA_VALUE_KEY_PREFIX = "Diff."

# TNL names the operation field differently across benchmark families: most use
# "operation", the segments benchmark uses "function", and the sort benchmark only
# carries the algorithm name in "performer". We take the first present of these.
_OPERATION_KEYS = ("operation", "function", "performer")


@dataclass(frozen=True, slots=True)
class ParsedMetrics:
    time: float
    time_median: float | None
    stddev: float | None
    stddev_time: float | None
    loops: int | None
    bandwidth: float | None
    cpu_cycles: float | None
    cpu_cycles_median: float | None
    cpu_cycles_stddev: float | None
    cpu_cycles_stddev_relative: float | None
    cpu_cycles_per_operation: float | None
    ops_per_loop: int | None


@dataclass(frozen=True, slots=True)
class ParsedRow:
    operation: str | None
    metrics: ParsedMetrics
    metadata: Mapping[str, str | None]
    extra_values: Mapping[str, str | None]


@dataclass(frozen=True, slots=True)
class SkippedLine:
    line_number: int
    reason: str


@dataclass(frozen=True, slots=True)
class ParsedLog:
    rows: Sequence[ParsedRow]
    skipped: Sequence[SkippedLine]


def _is_extra_value_key(key: str) -> bool:
    return key in _EXTRA_VALUE_KEYS or key.startswith(_EXTRA_VALUE_KEY_PREFIX)


def _to_text(value: Scalar) -> str | None:
    return None if value is None else str(value)


def _resolve_operation(row: Mapping[str, Scalar]) -> tuple[str | None, str | None]:
    """Return ``(operation_value, source_key)`` for a parsed log row.

    ``source_key`` is the key the operation was taken from (or ``None`` if the row
    has no recognizable operation field) so the caller can exclude it from metadata.
    """
    for key in _OPERATION_KEYS:
        value = normalize_nullable(row.get(key))
        if value:
            return str(value), key
    return None, None


def _parse_metrics(row: Mapping[str, Scalar], time: float) -> ParsedMetrics:
    return ParsedMetrics(
        time=time,
        time_median=convert_to_optional_float(row.get("time_median")),
        stddev=convert_to_optional_float(row.get("time_stddev", row.get("stddev"))),
        stddev_time=convert_to_optional_float(
            row.get("time_stddev/time", row.get("stddev/time"))
        ),
        loops=convert_to_optional_int(row.get("loops")),
        bandwidth=convert_to_optional_float(row.get("bandwidth")),
        cpu_cycles=convert_to_optional_float(row.get("cycles")),
        cpu_cycles_median=convert_to_optional_float(row.get("cycles_median")),
        cpu_cycles_stddev=convert_to_optional_float(row.get("cycles_stddev")),
        cpu_cycles_stddev_relative=convert_to_optional_float(
            row.get("cycles_stddev/cycles")
        ),
        cpu_cycles_per_operation=convert_to_optional_float(row.get("cycles/op")),
        ops_per_loop=convert_to_optional_int(row.get("ops_per_loop")),
    )


def _parse_row(row: Mapping[str, Scalar]) -> ParsedRow:
    time = convert_to_optional_float(row.get("time"))
    if time is None:
        # Failed benchmarks are logged as their metadata plus an "error" message and
        # no timing. Note that Eigen and ODESolvers also use "error" for the numerical
        # error of a successful result, so "error" alone does not mean a failure.
        raise ValueError(f"no measured time ({row.get('error', 'no error message')})")

    operation, operation_key = _resolve_operation(row)
    return ParsedRow(
        operation=operation,
        metrics=_parse_metrics(row, time),
        metadata={
            key: _to_text(value)
            for key, value in row.items()
            if key != operation_key
            and key not in _METRIC_SOURCE_KEYS
            and not _is_extra_value_key(key)
        },
        extra_values={
            key: _to_text(value)
            for key, value in row.items()
            if _is_extra_value_key(key)
        },
    )


def parse_metadata(path: str) -> dict[str, Scalar]:
    with open(path) as file:
        metadata = json.load(file)
    if not isinstance(metadata, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return metadata


def parse_log(path: str) -> ParsedLog:
    rows: list[ParsedRow] = []
    skipped: list[SkippedLine] = []

    with open(path) as file:
        for line_number, line in enumerate(file, start=1):
            line = line.strip()
            if not line.startswith("{"):
                continue

            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                skipped.append(SkippedLine(line_number, f"invalid JSON: {exc}"))
                continue

            try:
                parsed = _parse_row(row)
            except ValueError as exc:
                skipped.append(SkippedLine(line_number, str(exc)))
                continue
            rows.append(parsed)

    return ParsedLog(rows=rows, skipped=skipped)
